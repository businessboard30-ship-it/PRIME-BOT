# path: modules/clone_quiet.py
"""
Quiet server: while one server's data moves, the OLD clone does nothing there.
  * A database trigger refuses every write to that (server, old clone), whoever makes it. The transfer itself is let through.
  * The old clone also ignores events, commands and buttons from that server; the NEW clone waits until the move is verified.
auto_transfer_once() runs in each old clone: quiet, back up, move, verify. Leaving is done by clone_departure.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from modules import clone_takeover as tk

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 5
SETTLE_SECONDS = 15        # lets every process notice the quiet state and finish what it was doing
BYPASS = "SELECT set_config('app.clone_transfer', 'on', true)"      # lasts until the current transaction ends
_quiet: set = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS clone_quiet_servers (guild_id BIGINT NOT NULL, clone_id INTEGER NOT NULL, to_clone INTEGER NOT NULL,
  PRIMARY KEY (guild_id, clone_id));
CREATE OR REPLACE FUNCTION clone_quiet_guard() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
  IF current_setting('app.clone_transfer', true) IS DISTINCT FROM 'on' THEN
    IF TG_OP <> 'DELETE' AND EXISTS (SELECT 1 FROM clone_quiet_servers q WHERE q.guild_id = NEW.guild_id AND q.clone_id = NEW.clone_id) THEN
      RAISE EXCEPTION 'server % is moving: clone % cannot write', NEW.guild_id, NEW.clone_id;
    END IF;
    IF TG_OP <> 'INSERT' AND EXISTS (SELECT 1 FROM clone_quiet_servers q WHERE q.guild_id = OLD.guild_id AND q.clone_id = OLD.clone_id) THEN
      RAISE EXCEPTION 'server % is moving: clone % cannot write', OLD.guild_id, OLD.clone_id;
    END IF;
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $f$;
"""


async def install_guards(conn) -> None:
    from modules import clone_transfer as ct
    await conn.execute(_SCHEMA)
    tables, _ = await ct.discover_tables(conn)
    for t in tables:
        if not await conn.fetchval("SELECT 1 FROM pg_trigger WHERE tgname = 'clone_quiet' AND tgrelid = to_regclass($1)", f'"{t}"'):
            await conn.execute(f'CREATE TRIGGER clone_quiet BEFORE INSERT OR UPDATE OR DELETE ON "{t}" '
                               'FOR EACH ROW EXECUTE FUNCTION clone_quiet_guard()')


async def quiet(conn, guild_id: int, old: int, new: int) -> None:
    await install_guards(conn)
    await conn.execute("INSERT INTO clone_quiet_servers (guild_id, clone_id, to_clone) VALUES ($1,$2,$3) "
                       "ON CONFLICT (guild_id, clone_id) DO UPDATE SET to_clone = EXCLUDED.to_clone", guild_id, old, new)


async def unquiet(conn, guild_id: int, old: int) -> None:
    if await conn.fetchval("SELECT to_regclass('clone_quiet_servers') IS NOT NULL"):
        await conn.execute("DELETE FROM clone_quiet_servers WHERE guild_id = $1 AND clone_id = $2", guild_id, old)


async def is_quiet(conn, guild_id: int, old: int) -> bool:
    if not await conn.fetchval("SELECT to_regclass('clone_quiet_servers') IS NOT NULL"):
        return False
    return bool(await conn.fetchval("SELECT 1 FROM clone_quiet_servers WHERE guild_id = $1 AND clone_id = $2", guild_id, old))


def silenced(guild_id) -> bool:
    return guild_id is not None and guild_id in _quiet


async def refresh(my: int) -> None:
    global _quiet
    async with (await tk._pool()).acquire() as conn:
        if not await conn.fetchval("SELECT to_regclass('clone_quiet_servers') IS NOT NULL"):
            _quiet = set()
            return
        rows = await conn.fetch(
            "SELECT q.guild_id FROM clone_quiet_servers q WHERE q.clone_id = $1 OR (q.to_clone = $1 AND NOT EXISTS "
            "(SELECT 1 FROM clone_takeover_servers s WHERE s.guild_id = q.guild_id AND s.from_clone = q.clone_id AND s.verified))", my)
    _quiet = {r["guild_id"] for r in rows}


def _guild_of(arg):
    import discord
    if isinstance(arg, discord.Guild):
        return arg.id
    gid = getattr(arg, "guild_id", None)
    return gid if gid is not None else getattr(getattr(arg, "guild", None), "id", None)


async def auto_transfer_once(bot) -> Optional[int]:
    """Move at most one server. Needs replacement mode, server transfer, auto transfer and auto departure all switched on."""
    from modules import clone_server_takeover as sv, clone_redirect as cr, clone_transfer as ct
    my = bot.clone_id
    st = await tk.get_approval_state()
    sel = st["selected"]
    if sel is None or my == sel or not tk.in_scope(my, st.get("source")):
        return None
    if not all(tk.usable(k, st["approvals"], sel, st["paused"])
               for k in ("replacement_mode", "server_transfer", "auto_transfer_new", "auto_departure")):
        return None
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        await cr._table(conn)
        await conn.execute(_SCHEMA)
        skip = {r["guild_id"] for r in await conn.fetch(
            "SELECT guild_id FROM clone_takeover_servers WHERE from_clone = $1 "
            "UNION SELECT guild_id FROM clone_takeover_holds WHERE from_clone = $1 "
            "UNION SELECT guild_id FROM clone_moved_guilds WHERE clone_id = $1 AND paid", my)}
        target = None
        # a server left quiet with no result (restart or crash mid-move) is finished first
        stuck = {r["guild_id"] for r in await conn.fetch("SELECT guild_id FROM clone_quiet_servers WHERE clone_id = $1", my)}
        for guild in sorted(bot.guilds, key=lambda g: g.id not in stuck):
            if guild.id in skip:
                continue
            ctx = await sv._replacement_context(conn, guild.id, sel)
            if ctx["installed"] and ctx["db_ok"] and ctx["state"] == ct.LIVE:
                target = guild.id
                break
        if target is None:
            return None
        await quiet(conn, target, my, sel)
    await refresh(my)
    await asyncio.sleep(SETTLE_SECONDS)
    try:
        result = await sv.execute_server(target, my, 0, replace_fresh=True)
    except Exception:
        # it may or may not have committed: stay quiet, and the next pass finishes this server first
        logger.exception("[clone-quiet] move failed for guild %s; will retry", target)
        return target
    plan = result.get("plan") or {}
    if "verification" in result and not result["ok"]:
        await sv.rollback(target, my, 0)                # undo the part move, hold it, and let the old clone work again
    async with pool.acquire() as conn:
        if "verification" not in result:                # nothing was moved
            if plan and not plan.get("records") and not plan.get("source_refusal"):
                await conn.execute(                     # no data to move: verified as it stands
                    "INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, verified) "
                    "VALUES ($1,$2,$3,'verified',TRUE) ON CONFLICT DO NOTHING", target, my, sel)
            else:
                await unquiet(conn, target, my)         # carry on as before; the refusal is in the event log
                await conn.execute("INSERT INTO clone_takeover_holds (guild_id, from_clone, held_by) VALUES ($1,$2,0) "
                                   "ON CONFLICT DO NOTHING", target, my)     # shown on the dashboard, not retried by itself
                await conn.execute("INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status) "
                                   "VALUES ($1,$2,$3,'failed') ON CONFLICT DO NOTHING", target, my, sel)
    return target


async def _loop(bot) -> None:
    await bot.wait_until_ready()
    ticks = 0
    while True:
        try:
            await refresh(bot.clone_id)
            ticks += 1
            if ticks % 6 == 0:
                await auto_transfer_once(bot)
        except Exception:
            logger.exception("[clone-quiet] pass failed")
        await asyncio.sleep(REFRESH_SECONDS)


def install(bot) -> None:
    """Clones only: ignore events from quiet servers and run the automatic transfer."""
    if getattr(bot, "clone_id", None) is None or getattr(bot, "_clone_quiet_installed", False):
        return
    bot._clone_quiet_installed = True
    original = bot.dispatch

    def dispatch(event, *args, **kwargs):
        if event not in ("guild_join", "guild_remove", "interaction") and any(silenced(_guild_of(a)) for a in args):
            return
        return original(event, *args, **kwargs)

    bot.dispatch = dispatch
    bot._connection.dispatch = dispatch
    bot._clone_quiet_task = asyncio.create_task(_loop(bot))
