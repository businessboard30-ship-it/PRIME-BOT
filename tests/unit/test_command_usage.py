import asyncio
from datetime import date, timedelta

from discord_bot.cogs import _views_admin_panel_cmdusage as v
from modules import command_usage as cu


class _Cmd:
    def __init__(self, qualified_name): self.qualified_name = qualified_name


STATS = {"days": 7, "uses": 1000, "errors": 5, "commands": 12, "servers": 40, "dm": 30,
         "top": [("aichat", 500, 4, 30), ("ping", 250, 0, 38), ("admin panel", 10, 1, 1)],
         "used": {"aichat", "ping", "admin panel"},
         "top_servers": [(111, 300), (222, 100)], "trend": [10, 20, 40, 80, 160, 320, 370],
         "rising": [("aichat", 500, 100.0), ("newcmd", 15, 0.0)]}


def setup_function(_):
    cu._buffer.clear()


def test_record_counts_runs_and_crashes_per_server():
    cu.record(_Cmd("AIChat"), 111)
    cu.record(_Cmd("aichat"), 111)
    cu.record("aichat", 111, ok=False)
    cu.record(_Cmd("aichat"), None, clone_id=7)              # DM on a clone
    k = (cu._today(), "aichat", 111, -1)
    assert cu._buffer[k] == [3, 1]
    assert cu._buffer[(cu._today(), "aichat", 0, 7)] == [1, 0]


def test_record_ignores_unnamed_commands_and_never_raises():
    cu.record(None, 1)
    cu.record(object(), 1)
    cu.record(_Cmd("x"), "not-a-number")                     # bad guild id must not raise
    assert cu.pending() == 0


def test_flush_writes_upserts_and_keeps_rows_when_database_fails(monkeypatch):
    class Conn:
        def __init__(self): self.rows = None
        async def executemany(self, sql, rows):
            assert "ON CONFLICT" in sql
            self.rows = rows
    conn = Conn()

    class Pool:
        def acquire(self):
            class Ctx:
                async def __aenter__(s): return conn
                async def __aexit__(s, *a): return False
            return Ctx()

    async def pool(): return Pool()
    monkeypatch.setattr(cu, "_pool", pool)
    cu.record(_Cmd("ping"), 5)
    assert asyncio.run(cu.flush()) == 1 and conn.rows[0][1:] == ("ping", 5, -1, 1, 0) and cu.pending() == 0

    async def boom(): raise RuntimeError("db down")
    monkeypatch.setattr(cu, "_pool", boom)
    cu.record(_Cmd("ping"), 5)
    assert asyncio.run(cu.flush()) == 0 and cu.pending() == 1   # kept for the next try


def test_rising_needs_volume_and_a_real_jump():
    out = cu.rising({"a": 50, "b": 5, "c": 30, "d": 20}, {"a": 10.0, "b": 0.0, "c": 20.0, "d": 0.0})
    assert [r[0] for r in out] == ["a", "d"]                 # b too small, c under 2x its average
    assert out[1][2] == 0.0                                  # d is new


def test_sparkline_scales_and_handles_empty():
    assert cu.sparkline([]) == "" and cu.sparkline([0, 0]) == "▁▁"
    s = cu.sparkline([0, 5, 10])
    assert s[0] == "▁" and s[-1] == "█" and len(s) == 3


def test_render_shows_ranking_crashes_rising_servers_and_unused():
    text = "\n".join(cu.render(STATS, lambda g: {111: "Alpha"}.get(g, ""), "Last 7 days", ["aichat", "ping", "admin panel", "meme", "cat"]))
    assert "1,000 command runs" in text and "5 crashed (0.5%)" in text
    assert "1. `/aichat` — 500 (50% · 30 servers · 4 crashed)" in text
    assert "▲ `/newcmd` — 15 today, new this week" in text and "usually ~100/day" in text
    assert "**Alpha** `111` — 300" in text and "`222` — 100" in text
    assert "2 of 5 commands" in text and "`/cat`" in text and "`/meme`" in text
    assert "no user ids" in text.lower() or "no user " in text.lower()


def test_render_with_no_data_and_without_registered_list():
    assert "no commands recorded" in "\n".join(cu.render({**STATS, "uses": 0}, lambda g: "", "Today (UTC)"))
    assert "Not used" not in "\n".join(cu.render(STATS, lambda g: "", "Last 7 days"))


def test_collect_flushes_first_and_builds_stats(monkeypatch):
    today = cu._today()

    class Conn:
        async def fetchrow(self, sql, *a):
            return {"uses": 30, "errors": 1, "commands": 2, "servers": 3, "dm": 4}
        async def fetch(self, sql, *a):
            if "GROUP BY command ORDER BY u" in sql:
                return [{"command": "ping", "u": 20, "e": 0, "s": 3}]
            if "SELECT DISTINCT command" in sql:
                return [{"command": "ping"}]
            if "GROUP BY guild_id" in sql:
                return [{"guild_id": 9, "u": 20}]
            if "GROUP BY day" in sql:
                return [{"day": today, "u": 12}, {"day": today - timedelta(days=1), "u": 18}]
            if "day = $1" in sql:
                return [{"command": "ping", "u": 12}]
            return [{"command": "ping", "u": 7}]             # previous 7 days: 1/day

    class Pool:
        def acquire(self):
            class Ctx:
                async def __aenter__(s): return Conn()
                async def __aexit__(s, *a): return False
            return Ctx()

    async def pool(): return Pool()
    flushed = []
    async def fake_flush(): flushed.append(1)
    monkeypatch.setattr(cu, "_pool", pool)
    monkeypatch.setattr(cu, "flush", fake_flush)
    st = asyncio.run(cu.collect(7))
    assert flushed and st["uses"] == 30 and st["top"] == [("ping", 20, 0, 3)] and st["top_servers"] == [(9, 20)]
    assert st["trend"][-1] == 12 and st["trend"][-2] == 18 and len(st["trend"]) == 7
    assert st["rising"] == [("ping", 12, 1.0)]


class _Cog:
    bot = None


def test_view_loads_switches_range_and_survives_db_failure(monkeypatch):
    seen = []
    async def ok(days): seen.append(days); return STATS
    monkeypatch.setattr(v.command_usage, "collect", ok)
    view = v.CommandUsageView(_Cog(), 1)
    asyncio.run(view.load())
    assert seen == [7] and "1,000 command runs" in "\n".join(view.body())
    view.range_key = "90d"
    asyncio.run(view.load())
    assert seen == [7, 90]

    async def boom(days): raise RuntimeError("db")
    monkeypatch.setattr(v.command_usage, "collect", boom)
    view = v.CommandUsageView(_Cog(), 1)
    asyncio.run(view.load())
    assert "Couldn't read" in "\n".join(view.body())


def test_view_range_buttons_mark_the_current_choice():
    view = v.CommandUsageView(_Cog(), 1, range_key="30d")
    labels = {b.label: b.style for b in view.controls() if hasattr(b, "style")}
    import discord
    assert labels["30 days"] == discord.ButtonStyle.primary and labels["7 days"] == discord.ButtonStyle.secondary
    assert len(view.controls()) == 6
    assert v.CommandUsageView(_Cog(), 1, range_key="bogus").range_key == "7d"


def test_error_handler_counts_crashes_but_not_expired_interactions_and_never_breaks(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from discord_bot import bot as botmod
    monkeypatch.setattr(botmod, "logger", MagicMock())     # keep the real logging config untouched for other tests
    cu._buffer.clear()
    b = botmod.AnimeBotDiscord.__new__(botmod.AnimeBotDiscord)
    cmd = SimpleNamespace(name="setup", qualified_name="ticket setup")
    inter = SimpleNamespace(command=cmd, guild_id=5, response=SimpleNamespace(is_done=lambda: True))
    boom = app_commands_error(RuntimeError("bug"), cmd)
    try:
        asyncio.run(b._on_app_command_error(inter, boom))
    except Exception:
        pass                                            # the rest of the handler logs/replies; we only care about counting
    assert cu._buffer[(cu._today(), "ticket setup", 5, -1)] == [1, 1]
    cu._buffer.clear()
    # expired 3s window (10062) and an interaction with no guild_id: counted as a run in DMs (0), not as a crash, no exception
    asyncio.run(b._on_app_command_error(SimpleNamespace(command=cmd, response=SimpleNamespace(is_done=lambda: True)),
                                        app_commands_error(discord_not_found(), cmd)))
    assert cu._buffer[(cu._today(), "ticket setup", 0, -1)] == [1, 0]


def app_commands_error(original, cmd):
    from discord import app_commands
    return app_commands.CommandInvokeError(cmd, original)


def discord_not_found():
    import discord
    resp = type("R", (), {"status": 404, "reason": "Not Found"})()
    return discord.NotFound(resp, {"code": 10062, "message": "Unknown interaction"})
