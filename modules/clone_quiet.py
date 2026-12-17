# path: modules/clone_quiet.py
"""
Quiet server: while one server's data moves, the OLD clone does nothing there.
  * A database trigger refuses every write to that (server, old clone), whoever makes it. The transfer itself is let through.
  * The old clone also ignores events, commands and buttons from that server; the NEW clone waits until the move is verified.
auto_transfer_once() runs in every clone process, automatically: quiet, back up both sides, merge (old wins), verify.
Leaving is done by clone_departure and is never triggered from here.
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


BATCH = 3                      # servers handled per pass; the pass runs every 30 seconds
ORPHAN_SCAN_TICKS = 720        # hourly: the one wide scan, for old data in servers the old clone has no membership row in
RETRY_SECONDS = 600            # a server that could not start (replacement offline, paused...) is not retried for 10 minutes
_retry_after: dict = {}


def _backoff(guild_id: int, old: int) -> None:
    import time
    _retry_after[(guild_id, old)] = time.monotonic() + RETRY_SECONDS
    if len(_retry_after) > 5000:
        _retry_after.clear()


def _cooling(guild_id: int, old: int) -> bool:
    import time
    return _retry_after.get((guild_id, old), 0) > time.monotonic()


async def migrate_pair(guild_id: int, old: int, sel: int) -> Optional[str]:
    """Migrate one server from `old` into the replacement `sel`: go quiet, back up both sides, merge (old wins), verify.
    Safe to call from any process and any number of times: a database lock stops duplicates and a verified server is never redone.
    Never makes a bot leave. Returns 'verified', 'held' (unsafe: rolled back and held), 'busy', 'skipped' or None (will retry)."""
    from modules import clone_server_takeover as sv, clone_redirect as cr, main_bot_guard as mb
    if old is None or mb.is_main(old) or old == sel or _cooling(guild_id, old):
        return "skipped"
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        await cr._table(conn)
        await conn.execute(_SCHEMA)
        if await conn.fetchval(
                "SELECT 1 FROM clone_takeover_servers WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3 "
                "UNION ALL SELECT 1 FROM clone_takeover_holds WHERE guild_id = $1 AND from_clone = $2 "
                "UNION ALL SELECT 1 FROM clone_moved_guilds WHERE guild_id = $1 AND clone_id = $2 AND paid", guild_id, old, sel):
            return "skipped"
        pre = await sv.plan(guild_id, old)               # read-only: cheap refusal before anything goes quiet
        if not pre.get("approved"):
            _backoff(guild_id, old)
            return None
        refusal = pre.get("source_refusal") or ""
        if pre.get("held") or (refusal and "ONLINE" not in refusal):   # a live old clone is fine: it goes quiet just below
            return "skipped"
        if not preflight_ok(pre):
            _backoff(guild_id, old)
            return None
        await quiet(conn, guild_id, old, sel)
    await refresh(sel)
    await asyncio.sleep(SETTLE_SECONDS)
    try:
        result = await sv.execute_server(guild_id, old, 0, automatic=True)
    except Exception:
        logger.exception("[clone-quiet] move failed for guild %s; will retry", guild_id)   # stays quiet: the next pass finishes it first
        return None
    if result.get("busy"):
        return "busy"                                    # another process is running this exact migration
    plan = result.get("plan") or {}
    if "verification" in result and not result["ok"] and not result.get("aborted"):
        await sv.rollback(guild_id, old, 0)             # undo the part move, hold it, and let the old clone work again
    async with pool.acquire() as conn:
        if "verification" not in result:                 # nothing was moved
            if plan and not plan.get("records") and not plan.get("source_refusal") and plan.get("allowed") is False \
                    and not plan.get("held") and preflight_ok(plan) and plan.get("approved"):
                await conn.execute(                      # no data to move: verified as it stands, and the old clone keeps working here
                    "INSERT INTO clone_takeover_servers (guild_id, from_clone, to_clone, status, verified, automatic) "
                    "VALUES ($1,$2,$3,'completed',TRUE,TRUE) ON CONFLICT DO NOTHING", guild_id, old, sel)
                await unquiet(conn, guild_id, old)
                return "verified"
            await unquiet(conn, guild_id, old)           # transient (replacement offline, paused): carry on as before, try again later
            _backoff(guild_id, old)
            return None
        if result["ok"]:
            return "verified"
        if result.get("aborted"):
            await unquiet(conn, guild_id, old)           # nothing changed: the old clone carries on; held below
        await conn.execute("INSERT INTO clone_takeover_holds (guild_id, from_clone, held_by) VALUES ($1,$2,0) "
                           "ON CONFLICT DO NOTHING", guild_id, old)     # shown on the dashboard, not retried by itself
    return "held"


def preflight_ok(plan: dict) -> bool:
    """Pure. The replacement-side checks of a plan() result all passed (unavailable ones do not block)."""
    return not any(c.get("status") == "fail" for c in plan.get("checks", []))


async def _state(conn, my: int):
    """(selection state, replacement id, set of in-scope old clone ids that are not live, set of all in-scope old ids)."""
    st = await tk.get_approval_state()
    sel = st["selected"]
    if sel is None or st["paused"]:
        return None
    from modules import clone_transfer as ct
    bots = await conn.fetch("SELECT clone_id, status, last_heartbeat FROM discord_cloned_bots")
    states = {r["clone_id"]: ct.classify_source(dict(r), r["last_heartbeat"]) for r in bots}
    olds = {c for c in states if c != sel and tk.in_scope(c, st.get("source"))}
    return sel, states, olds


async def pending_servers(conn, sel: int, olds: list, guild_ids: Optional[list] = None, limit: int = BATCH) -> list:
    """(guild_id, old) pairs where the replacement and an old clone are both recorded in the server (or the old one left but is still
    recorded) and no run, hold or paid redirect exists yet. One indexed membership query: no table scans, no per-server queries."""
    if not olds:
        return []
    rows = await conn.fetch(
        "SELECT n.guild_id, o.clone_id AS old FROM discord_guilds n JOIN discord_guilds o ON o.guild_id = n.guild_id "
        "AND o.clone_id = ANY($2::int[]) WHERE n.clone_id = $1 AND n.left_at IS NULL "
        "AND ($4::bigint[] IS NULL OR n.guild_id = ANY($4::bigint[])) "
        "AND NOT EXISTS (SELECT 1 FROM clone_takeover_servers s WHERE s.guild_id = n.guild_id AND s.from_clone = o.clone_id AND s.to_clone = n.clone_id) "
        "AND NOT EXISTS (SELECT 1 FROM clone_takeover_holds h WHERE h.guild_id = n.guild_id AND h.from_clone = o.clone_id) "
        "ORDER BY EXISTS (SELECT 1 FROM clone_quiet_servers q WHERE q.guild_id = n.guild_id AND q.clone_id = o.clone_id) DESC, n.guild_id "
        "LIMIT $3", sel, olds, limit * 4, guild_ids)
    return [(r["guild_id"], r["old"]) for r in rows if not _cooling(r["guild_id"], r["old"])][:limit]


async def auto_transfer_once(bot, tick: int = 1) -> Optional[int]:
    """One automatic pass, run by every clone process. The replacement's process migrates every server where an old clone has
    data and is not live; an old clone's own process migrates its live servers (it goes quiet there first). No approval is
    needed; pause stops it. Handles servers that joined before this feature as well as new joins, because it works from the
    membership table, not from join events. At most BATCH servers per pass."""
    from modules import clone_server_takeover as sv, clone_redirect as cr, clone_transfer as ct
    my = bot.clone_id
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        await cr._table(conn)
        await conn.execute(_SCHEMA)
        got = await _state(conn, my)
        if got is None:
            return None
        sel, states, olds = got
        if my == sel:
            ready = [c for c in olds if states.get(c) != ct.LIVE]        # live clones migrate themselves (below)
            pairs = await pending_servers(conn, sel, ready)
            if tick % ORPHAN_SCAN_TICKS == 0:
                tables, _ = await ct.discover_tables(conn)
                for old in ready:
                    for g in await ct.servers_to_move(conn, tables, old, sel, limit=BATCH):
                        if (g, old) not in pairs and not _cooling(g, old):
                            pairs.append((g, old))
        elif my in olds:
            pairs = await pending_servers(conn, sel, [my], [g.id for g in bot.guilds])
        else:
            return None
    last = None
    for guild_id, old in pairs[:BATCH]:
        outcome = await migrate_pair(guild_id, old, sel)
        if outcome in ("verified", "held"):
            last = guild_id
    return last


async def _loop(bot) -> None:
    await bot.wait_until_ready()
    ticks = 0
    while True:
        try:
            await refresh(bot.clone_id)
            ticks += 1
            if ticks % 6 == 0:
                await auto_transfer_once(bot, ticks // 6)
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
