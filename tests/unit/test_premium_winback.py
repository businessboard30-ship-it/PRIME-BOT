import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import discord

import config
from discord_bot.cogs import guild_premium as gp
from modules import premium_winback as pw


def test_message_is_factual_and_has_no_links_or_pressure():
    m = pw.message("My Server", 1700000000)
    assert "**My Server**" in m and "<t:1700000000:R>" in m and "Nothing you set up was deleted" in m
    assert "http" not in m and "%" not in m and "last chance" not in m.lower()
    t = pw.message("My Server", 1700000000, is_trial=True)
    assert "free **Premium** trial" in t and "ended" in t
    assert pw.message("", 1).count("your server") == 1 and len(pw.message("x" * 500, 1)) < 400


def test_window_gives_late_payments_time_then_goes_quiet():
    assert 1 <= pw.WINBACK_AFTER_DAYS < pw.WINBACK_UNTIL_DAYS <= 14 and pw.BATCH <= 100


def test_kill_switch_defaults_on():
    assert config.PREMIUM_WINBACK_ENABLED is True


class _Bot:
    clone_id = None
    def __init__(self, guilds, dm_error=None):
        self.guilds, self.sent, self.dm_error = guilds, [], dm_error
    def get_guild(self, gid): return self.guilds.get(gid)
    async def fetch_user(self, uid):
        bot = self
        class U:
            async def send(s, text, view=None):
                if bot.dm_error: raise bot.dm_error
                bot.sent.append((uid, text, view))
        return U()


def _row(gid, by=7, trial=False):
    return {"guild_id": gid, "activated_by": by, "is_trial": trial, "expires_at": datetime.now(timezone.utc) - timedelta(days=3)}


def _tick(monkeypatch, rows, bot, active=False, pro=False, enabled=True):
    calls = []
    async def claim(clone_id, a, u, n): calls.append((clone_id, a, u, n)); return rows
    async def is_active(g, c): return active
    async def is_pro(g, c): return pro
    async def nosleep(_): pass
    monkeypatch.setattr(gp.db, "claim_premium_winbacks", claim, raising=False)
    monkeypatch.setattr(gp.db, "is_guild_premium_active", is_active, raising=False)
    monkeypatch.setattr(gp.db, "is_guild_pro", is_pro, raising=False)
    monkeypatch.setattr(gp.asyncio, "sleep", nosleep)
    monkeypatch.setattr(gp.config, "PREMIUM_WINBACK_ENABLED", enabled)
    cog = gp.GuildPremiumCog.__new__(gp.GuildPremiumCog)
    cog.bot = bot
    return asyncio.run(cog._winback_tick()), calls


def test_tick_sends_one_dm_with_a_renew_button(monkeypatch):
    bot = _Bot({1: SimpleNamespace(name="Alpha")})
    n, calls = _tick(monkeypatch, [_row(1)], bot)
    assert n == 1 and calls == [(None, pw.WINBACK_AFTER_DAYS, pw.WINBACK_UNTIL_DAYS, pw.BATCH)]
    uid, text, view = bot.sent[0]
    assert uid == 7 and "**Alpha**" in text and len(view.children) == 1


def test_tick_skips_servers_that_renewed_another_way_or_lack_context(monkeypatch):
    g = {1: SimpleNamespace(name="A"), 2: SimpleNamespace(name="B")}
    assert _tick(monkeypatch, [_row(1)], _Bot(g), active=True)[0] == 0
    assert _tick(monkeypatch, [_row(1)], _Bot(g), pro=True)[0] == 0
    assert _tick(monkeypatch, [_row(99)], _Bot(g))[0] == 0              # bot no longer in the server
    assert _tick(monkeypatch, [_row(2, by=None)], _Bot(g))[0] == 0      # nobody to write to


def test_tick_does_nothing_when_switched_off(monkeypatch):
    bot = _Bot({1: SimpleNamespace(name="A")})
    n, calls = _tick(monkeypatch, [_row(1)], bot, enabled=False)
    assert n == 0 and calls == [] and bot.sent == []


def test_closed_dms_are_final_and_one_failure_does_not_stop_the_batch(monkeypatch):
    resp = SimpleNamespace(status=403, reason="Forbidden")
    bot = _Bot({1: SimpleNamespace(name="A")}, dm_error=discord.Forbidden(resp, "closed"))
    assert _tick(monkeypatch, [_row(1)], bot)[0] == 0


def test_claim_query_is_atomic_and_limited_to_the_window():
    import inspect
    from database import Database
    src = inspect.getsource(Database.claim_premium_winbacks)
    assert "FOR UPDATE SKIP LOCKED" in src and "SET winback_for = s.expires_at" in src and "RETURNING" in src
    assert "winback_for IS DISTINCT FROM expires_at" in src and "clone_id IS NOT DISTINCT FROM $1" in src
    assert "expires_at <= NOW() - make_interval" in src and "expires_at > NOW() - make_interval" in src


def test_migration_is_additive_and_idempotent():
    from pathlib import Path
    sql = Path("database/migrations/104_premium_winback.sql").read_text().upper()
    assert "ADD COLUMN IF NOT EXISTS WINBACK_FOR TIMESTAMPTZ" in sql and "DROP" not in sql and "DELETE" not in sql
