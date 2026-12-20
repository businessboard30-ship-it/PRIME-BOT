"""
Owner-panel Batch 6 data helpers: health dashboard, server inspector and user
inspector. The screens live in discord_bot/cogs/_views_admin_panel_inspect.py.

Nothing here adds a command or a table. Reads use plain SELECTs on tables that
already exist; the only writes are `reset_xp` and the helpers the panel already
uses elsewhere (blacklist, premium revoke, economy adjust).

Health reads never raise: a broken probe is reported as "unknown" so the
dashboard still opens when the thing you're trying to diagnose is what's broken.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PROCESS_STARTED = time.time()      # close enough to process start: imported when the cog loads
HEARTBEAT_STALE_MIN = 15           # clones touch last_heartbeat every 5 minutes (bot.py)
ERROR_WINDOW_S = 3600
MAX_COINS = 10 ** 9


async def _pool():
    from database import get_pool  # lazy: keeps this module importable in tests
    return await get_pool()


# ── formatting ───────────────────────────────────────────────────────────

def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def age_text(dt: Optional[datetime], now: Optional[datetime] = None) -> str:
    if dt is None:
        return "never"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return format_duration((now - dt).total_seconds()) + " ago"


# ── health: process / bot ────────────────────────────────────────────────

def memory_mb() -> Optional[float]:
    """Resident memory of this process, or None when it can't be read."""
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except Exception:
        logger.debug("swallowed exception in memory_mb", exc_info=True)
        pass
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0   # peak, in MB on Linux
    except Exception:
        logger.debug("swallowed exception in memory_mb", exc_info=True)
        return None


def bot_snapshot(bot: Any) -> Dict[str, Any]:
    latency = None
    try:
        raw = bot.latency
        if raw is not None and not math.isnan(raw) and not math.isinf(raw):
            latency = round(raw * 1000)
    except Exception:
        logger.debug("swallowed exception in bot_snapshot", exc_info=True)
        pass
    try:
        servers = len(bot.guilds)
    except Exception:
        logger.debug("swallowed exception in bot_snapshot", exc_info=True)
        servers = None
    try:
        cogs = len(bot.cogs)
    except Exception:
        logger.debug("swallowed exception in bot_snapshot", exc_info=True)
        cogs = None
    return {
        "latency_ms": latency,
        "uptime": format_duration(time.time() - PROCESS_STARTED),
        "memory_mb": memory_mb(),
        "servers": servers,
        "cogs": cogs,
    }


def loop_report(bot: Any) -> Tuple[int, List[str]]:
    """(running_count, names of started-but-stopped loops). Only loops a cog has
    actually touched show up, which is exactly the set that was meant to run."""
    running, stopped = 0, []
    try:
        from discord.ext import tasks
    except Exception:
        logger.debug("swallowed exception in loop_report", exc_info=True)
        return 0, []
    try:
        cogs = list(bot.cogs.items())
    except Exception:
        logger.debug("swallowed exception in loop_report", exc_info=True)
        return 0, []
    for cog_name, cog in cogs:
        try:
            attrs = list(vars(cog).items())
        except Exception:
            logger.debug("swallowed exception in loop_report", exc_info=True)
            continue
        for attr, val in attrs:
            if not isinstance(val, tasks.Loop):
                continue
            try:
                if val.is_running():
                    running += 1
                else:
                    stopped.append(f"{cog_name}.{attr}")
            except Exception:
                logger.debug("swallowed exception in loop_report", exc_info=True)
                stopped.append(f"{cog_name}.{attr}")
    return running, sorted(stopped)


def error_counts(window_s: int = ERROR_WINDOW_S, now: Optional[float] = None) -> Tuple[int, int]:
    """(errors, warnings) in the last `window_s` seconds, from the in-memory log
    buffer (this process only, newest 200 WARNING+ records)."""
    try:
        from modules import admin_ops
        entries = admin_ops.recent_logs(limit=admin_ops.LOG_CAPACITY, mode="warnings")
    except Exception:
        logger.debug("swallowed exception in error_counts", exc_info=True)
        return 0, 0
    cutoff = (now if now is not None else time.time()) - window_s
    errors = warnings = 0
    for e in entries:
        if e.ts < cutoff:
            continue
        if e.level >= logging.ERROR:
            errors += 1
        else:
            warnings += 1
    return errors, warnings


async def db_ping() -> Optional[float]:
    """Round-trip of `SELECT 1` in ms, or None when the database can't be reached."""
    try:
        pool = await _pool()
        started = time.perf_counter()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return (time.perf_counter() - started) * 1000.0
    except Exception:
        logger.debug("[admin-inspect] db ping failed", exc_info=True)
        return None


async def clone_heartbeats() -> Optional[List[dict]]:
    """Active clones with their last heartbeat, or None if it can't be read."""
    try:
        pool = await _pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT clone_id, bot_username, last_heartbeat FROM discord_cloned_bots "
                "WHERE status = 'active' ORDER BY clone_id ASC")
        return [dict(r) for r in rows]
    except Exception:
        logger.debug("[admin-inspect] clone heartbeats unavailable", exc_info=True)
        return None


def quiet_clones(rows: List[dict], now: Optional[datetime] = None) -> List[dict]:
    """Clones whose heartbeat is missing or older than HEARTBEAT_STALE_MIN."""
    now = now or datetime.now(timezone.utc)
    out = []
    for r in rows:
        hb = r.get("last_heartbeat")
        if hb is None:
            out.append(r)
            continue
        if hb.tzinfo is None:
            hb = hb.replace(tzinfo=timezone.utc)
        if (now - hb).total_seconds() > HEARTBEAT_STALE_MIN * 60:
            out.append(r)
    return out


# ── server inspector ─────────────────────────────────────────────────────

async def server_rows(guild_id: int) -> List[dict]:
    """One row per bot (main bot and/or clones) that has ever been in this server."""
    pool = await _pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT g.guild_id, g.clone_id, g.guild_name, g.member_count, g.owner_id,
                   g.joined_at, g.left_at, c.bot_username
            FROM discord_guilds g
            LEFT JOIN discord_cloned_bots c ON c.clone_id = g.clone_id
            WHERE g.guild_id = $1
            ORDER BY g.left_at IS NOT NULL, g.joined_at DESC
            """, guild_id)
    return [dict(r) for r in rows]


async def server_extras(guild_id: int) -> dict:
    """Block entry, premium subscriptions and report counts for one server."""
    pool = await _pool()
    async with pool.acquire() as conn:
        blocked = await conn.fetchrow(
            "SELECT reason, created_at FROM bot_blacklist WHERE kind = 'guild' AND target_id = $1", guild_id)
        premium = await conn.fetch(
            "SELECT clone_id, expires_at FROM discord_guild_subscriptions WHERE guild_id = $1", guild_id)
        reports = await conn.fetch(
            "SELECT status, COUNT(*) AS n FROM server_listing_reports WHERE guild_id = $1 GROUP BY status",
            guild_id)
    return {
        "blocked": dict(blocked) if blocked else None,
        "premium": [dict(r) for r in premium],
        "reports": {r["status"]: r["n"] for r in reports},
    }


# Discord permission bits, in the order the dashboard lists them.
PERMISSION_BITS = [
    ("Administrator", 3), ("Manage Server", 5), ("Manage Roles", 28), ("Manage Channels", 4),
    ("Manage Webhooks", 29), ("Manage Messages", 13), ("Manage Nicknames", 27), ("Manage Threads", 34),
    ("Manage Expressions", 30), ("View Audit Log", 7), ("Kick Members", 1), ("Ban Members", 2),
    ("Moderate Members", 40), ("Create Invite", 0), ("View Channels", 10), ("Send Messages", 11),
    ("Send Messages in Threads", 38), ("Create Public Threads", 35), ("Embed Links", 14),
    ("Attach Files", 15), ("Add Reactions", 6), ("Use External Emojis", 18), ("Mention Everyone", 17),
    ("Read Message History", 16), ("Use Application Commands", 31), ("Connect", 20), ("Speak", 21),
]
ADMINISTRATOR = 1 << 3
# What the bot needs to do its usual work; reported when missing.
RECOMMENDED = ["View Channels", "Send Messages", "Embed Links", "Attach Files", "Read Message History",
               "Add Reactions", "Manage Roles", "Manage Messages"]


def permission_names(bits: int) -> List[str]:
    """Names of the permissions set in `bits`; Administrator implies every one of them."""
    if bits & ADMINISTRATOR:
        return [n for n, _ in PERMISSION_BITS]
    return [n for n, b in PERMISSION_BITS if bits & (1 << b)]


def compute_base_permissions(guild_id: int, owner_id: Optional[int], member_id: int,
                             member_role_ids: List[int], roles: List[dict]) -> int:
    """Server-level permissions of one member: @everyone role plus their roles; the owner has all."""
    if owner_id is not None and int(owner_id) == int(member_id):
        return (1 << 53) - 1
    by_id = {int(r["id"]): int(r.get("permissions") or 0) for r in roles}
    bits = by_id.get(int(guild_id), 0)
    for rid in member_role_ids:
        bits |= by_id.get(int(rid), 0)
    return bits


async def bot_permissions(guild_id: int, clone_id: Optional[int], owner_id: Optional[int] = None) -> dict:
    """The main bot's server-level permissions in one server, read over Discord REST (works from the web
    process); a clone is asked through the owner_clone_jobs queue so its token never reaches the web process. Never raises."""
    import aiohttp
    from config import DISCORD_BOT_TOKEN
    if clone_id is not None:
        from modules import owner_clone_jobs as ocj
        res = await ocj.ask(int(clone_id), "permissions", guild_id)
        if res is None:
            return {"available": False, "reason": "The clone didn't answer (it may be stopped)."}
        if not res.get("ok"):
            return {"available": False, "reason": res.get("message") or "Not available."}
        return {"available": True, "administrator": bool(res.get("administrator")),
                "permissions": res.get("permissions") or [], "missing": res.get("missing") or []}
    if not DISCORD_BOT_TOKEN:
        return {"available": False, "reason": "No bot token on the web process."}
    base = "https://discord.com/api/v10"
    hdr = {"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10), headers=hdr) as ses:
            async with ses.get(f"{base}/users/@me") as r:
                if r.status != 200:
                    return {"available": False, "reason": f"Discord said {r.status}."}
                bot_id = int((await r.json())["id"])
            async with ses.get(f"{base}/guilds/{guild_id}/members/{bot_id}") as r:
                if r.status in (403, 404):
                    return {"available": False, "reason": "The bot is not in that server."}
                if r.status != 200:
                    return {"available": False, "reason": f"Discord said {r.status}."}
                member_roles = [int(x) for x in (await r.json()).get("roles", [])]
            async with ses.get(f"{base}/guilds/{guild_id}/roles") as r:
                if r.status != 200:
                    return {"available": False, "reason": f"Discord said {r.status}."}
                roles = await r.json()
    except Exception:
        logger.exception("bot permission lookup failed")
        return {"available": False, "reason": "Couldn't reach Discord."}
    bits = compute_base_permissions(guild_id, owner_id, bot_id, member_roles, roles)
    names = permission_names(bits)
    return {"available": True, "administrator": bool(bits & ADMINISTRATOR), "permissions": names,
            "missing": [n for n in RECOMMENDED if n not in names]}


async def leave_guild(guild_id: int, clone_id: Optional[int] = None) -> Tuple[bool, str]:
    """Makes a bot leave one server (main bot over Discord REST, a clone through the owner_clone_jobs queue). Returns (ok, message); never raises.
    A bot that owns the server can't leave it."""
    import aiohttp
    from config import DISCORD_BOT_TOKEN
    if clone_id is not None:
        from modules import owner_clone_jobs as ocj
        res = await ocj.ask(int(clone_id), "leave", guild_id)
        if res is None:
            return False, "The clone didn't answer (it may be stopped)."
        if res.get("ok"):
            try:
                from database import db
                await db.mark_discord_guild_left(guild_id, int(clone_id))
            except Exception:
                logger.exception("clone leave: marking the row left failed")
        return bool(res.get("ok")), res.get("message") or ""
    if not DISCORD_BOT_TOKEN:
        return False, "No bot token on the web process."
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),
                                         headers={"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}) as ses:
            async with ses.delete(f"https://discord.com/api/v10/users/@me/guilds/{guild_id}") as r:
                if r.status in (200, 204):
                    pass
                elif r.status == 404:
                    return False, "The bot is not in that server."
                else:
                    return False, f"Discord refused ({r.status})."
    except Exception:
        logger.exception("leave guild failed")
        return False, "Couldn't reach Discord."
    try:
        from database import db
        await db.mark_discord_guild_left(guild_id, None)   # the bot's own leave event does this too; harmless twice
    except Exception:
        logger.exception("leave guild: marking the row left failed")
    return True, "The bot left the server."


async def clear_warns(guild_id: int) -> int:
    """Deletes every warn recorded in one server (all members). Returns how many rows went."""
    pool = await _pool()
    async with pool.acquire() as conn:
        res = await conn.execute("DELETE FROM user_warns WHERE chat_id = $1", int(guild_id))
    try:
        return int(res.rsplit(" ", 1)[-1])
    except (ValueError, AttributeError):
        return 0


def premium_active(expires_at: Optional[datetime], grace_days: int = 0,
                   now: Optional[datetime] = None) -> bool:
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return (now - expires_at).total_seconds() < grace_days * 86400


# ── user inspector ───────────────────────────────────────────────────────

async def user_card(user_id: int) -> dict:
    """Everything the panel shows about one person, in one round of queries."""
    pool = await _pool()
    async with pool.acquire() as conn:
        name = await conn.fetchval("SELECT username FROM discord_username_cache WHERE user_id = $1", user_id)
        blocked = await conn.fetchrow(
            "SELECT reason, created_at FROM bot_blacklist WHERE kind = 'user' AND target_id = $1", user_id)
        owned = await conn.fetch(
            "SELECT guild_id, clone_id, guild_name FROM discord_guilds "
            "WHERE owner_id = $1 AND left_at IS NULL ORDER BY joined_at DESC LIMIT 10", user_id)
        clones = await conn.fetch(
            "SELECT clone_id, bot_username, status FROM discord_cloned_bots "
            "WHERE owner_id = $1 ORDER BY clone_id ASC LIMIT 10", user_id)
        xp = await conn.fetch(
            """
            SELECT x.guild_id, x.clone_id, x.total_xp, x.level, g.guild_name
            FROM discord_xp x
            LEFT JOIN discord_guilds g
                   ON g.guild_id = x.guild_id AND g.clone_id IS NOT DISTINCT FROM x.clone_id
            WHERE x.user_id = $1 ORDER BY x.total_xp DESC LIMIT 5
            """, user_id)
        xp_servers = await conn.fetchval("SELECT COUNT(*) FROM discord_xp WHERE user_id = $1", user_id)
        eco = await conn.fetchrow(
            "SELECT COALESCE(SUM(balance), 0) AS total, COUNT(*) AS n "
            "FROM discord_economy_balances WHERE user_id = $1", user_id)
        pays = await conn.fetch(
            "SELECT status, COUNT(*) AS n, COALESCE(SUM(amount_usd), 0) AS total "
            "FROM payments WHERE user_id = $1 GROUP BY status ORDER BY status", user_id)
    return {
        "user_id": user_id,
        "username": name,
        "blocked": dict(blocked) if blocked else None,
        "owned": [dict(r) for r in owned],
        "clones": [dict(r) for r in clones],
        "xp": [dict(r) for r in xp],
        "xp_servers": int(xp_servers or 0),
        "coins_total": int(eco["total"]) if eco else 0,
        "coins_servers": int(eco["n"]) if eco else 0,
        "payments": [dict(r) for r in pays],
    }


async def reset_xp(user_id: int, guild_id: int, clone_id: Optional[int]) -> bool:
    """Zero one person's XP and level in one server. The row stays."""
    pool = await _pool()
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE discord_xp SET total_xp = 0, level = 0 "
            "WHERE user_id = $1 AND guild_id = $2 AND clone_id IS NOT DISTINCT FROM $3",
            user_id, guild_id, clone_id)
    return not result.endswith(" 0")


async def sync_roles_rest(user_id: int, guild_id: int, clone_id: Optional[int], new_level: int) -> Optional[Dict[str, int]]:
    """Gives/removes level-reward roles over Discord REST (works from the web process too). Main bot only:
    a clone's token isn't available here, so clone servers return None and sync on the member's next level-up."""
    import aiohttp
    from config import DISCORD_BOT_TOKEN
    from database import db
    from modules import xp_admin as xa
    if clone_id is not None or not DISCORD_BOT_TOKEN:
        return None
    base = f"https://discord.com/api/v10/guilds/{guild_id}"
    hdr = {"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}
    try:
        rows = await db.get_level_roles(guild_id, clone_id=None)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15), headers=hdr) as ses:
            async with ses.get(f"{base}/members/{user_id}") as r:
                if r.status != 200:
                    return None            # not in the server (or bot can't see them)
                have = [int(x) for x in (await r.json()).get("roles", [])]
            async with ses.get(f"{base}/roles") as r:
                existing = {int(x["id"]) for x in (await r.json())} if r.status == 200 else None
            add, remove = xa.roles_to_change(rows, have, new_level, existing)
            done = {"added": 0, "removed": 0, "failed": 0}
            for rid, adding in [(i, False) for i in remove] + [(i, True) for i in add]:
                async with ses.request("PUT" if adding else "DELETE", f"{base}/members/{user_id}/roles/{rid}",
                                       headers={"X-Audit-Log-Reason": "owner level/XP change"}) as r:
                    if r.status in (200, 204):
                        done["added" if adding else "removed"] += 1
                    else:
                        done["failed"] += 1
            return done
    except Exception:
        logger.exception("role sync over REST failed")
        return None


async def change_member_xp(user_id: int, guild_id: int, clone_id: Optional[int], mode: str,
                           amount: Optional[int]) -> Dict[str, Any]:
    """Owner override of one person's XP in one server. mode: level | xp | add | reduce | reset.
    Level lands on that level's first XP. Syncs level-reward roles afterwards (main bot). Raises ValueError on bad input."""
    from database import db
    from modules import xp_admin as xa
    from modules.leveling import compute_level
    err = xa.validate_amount(mode, amount)
    if err:
        raise ValueError(err)
    before = await db.get_xp(guild_id, user_id, clone_id=clone_id)
    old_xp = int(before["total_xp"]) if before else 0
    new_xp, new_level = xa.plan_change(old_xp, mode, int(amount or 0))
    if mode == "add":
        row = await db.add_xp(guild_id, user_id, int(amount), new_level, clone_id=clone_id, count_nice=False)
        new_xp = int(row["total_xp"])
        new_level = compute_level(new_xp)
        old_xp = new_xp - int(amount)
        old_level = compute_level(old_xp)
    else:
        prev = await db.set_xp(guild_id, user_id, new_xp, new_level, clone_id=clone_id)
        old_xp, old_level = prev["total_xp"], prev["level"]
    roles = await sync_roles_rest(user_id, guild_id, clone_id, new_level)
    return {"old_xp": old_xp, "old_level": old_level, "new_xp": new_xp, "new_level": new_level, "roles": roles}


async def set_member_xp(user_id: int, guild_id: int, clone_id: Optional[int], mode: str, amount: Optional[int]) -> Dict[str, Any]:
    """Kept for the Discord panel modal (level / xp only)."""
    if mode not in ("level", "xp"):
        raise ValueError("Pick level or XP.")
    return await change_member_xp(user_id, guild_id, clone_id, mode, amount)


async def user_xp_all(user_id: int) -> List[dict]:
    """Every server this person has XP in (all bots), highest first."""
    pool = await _pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT x.guild_id, x.clone_id, x.level, x.total_xp, g.guild_name
            FROM discord_xp x
            LEFT JOIN LATERAL (SELECT guild_name FROM discord_guilds g
                               WHERE g.guild_id = x.guild_id AND g.clone_id IS NOT DISTINCT FROM x.clone_id LIMIT 1) g ON TRUE
            WHERE x.user_id = $1 ORDER BY x.total_xp DESC LIMIT 50
            """, user_id)
    return [dict(r) for r in rows]


async def find_users(text: str, limit: int = 10) -> List[dict]:
    """Username search over the cache (case-insensitive contains)."""
    text = (text or "").strip()
    if len(text) < 2:
        return []
    pool = await _pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT user_id, username FROM discord_username_cache WHERE username ILIKE $1 ORDER BY username LIMIT $2",
            "%" + text.replace("%", "").replace("_", "\\_") + "%", limit)
    return [dict(r) for r in rows]


# ── input parsing shared by the modals ───────────────────────────────────

def parse_snowflake(raw: str) -> Optional[int]:
    raw = (raw or "").strip()
    if not raw.isdigit() or not (10 <= len(raw) <= 20):
        return None
    return int(raw)


def parse_clone(raw: str) -> Tuple[bool, Optional[int]]:
    """(ok, clone_id). Empty means the main bot (clone_id None)."""
    raw = (raw or "").strip()
    if not raw:
        return True, None
    if not raw.isdigit():
        return False, None
    return True, int(raw)


def parse_coins(raw: str) -> Optional[int]:
    """A signed whole number, non-zero, within +/- MAX_COINS."""
    raw = (raw or "").strip().replace(",", "")
    sign = 1
    if raw[:1] in ("+", "-"):
        sign = -1 if raw[0] == "-" else 1
        raw = raw[1:]
    if not raw.isdigit():
        return None
    value = sign * int(raw)
    if value == 0 or abs(value) > MAX_COINS:
        return None
    return value


# ── server list (web owner area; also usable by the Discord panel) ───────

SERVER_PAGE = 25


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def server_list(query: str = "", clone: Optional[str] = None, active_only: bool = True,
                      page: int = 0, per_page: int = SERVER_PAGE) -> dict:
    """Servers (main bot + clones) with search and paging. Read-only.
    query: part of a name, or an exact server id. clone: None = all, 'main' = main bot only,
    or a clone id. Returns {'rows': [...], 'total': N}."""
    q = (query or "").strip()[:100]
    per_page = max(1, min(int(per_page), 100))
    offset = max(0, int(page)) * per_page
    clone_main = clone == "main"
    clone_id = int(clone) if clone and clone != "main" and str(clone).isdigit() else None
    args = [q or None, _like_escape(q) if q else None, clone_main, clone_id, bool(active_only)]
    where = ("WHERE ($1::text IS NULL OR g.guild_name ILIKE '%' || $2 || '%' ESCAPE '\\' OR g.guild_id::text = $1) "
             "AND (NOT $3::bool OR g.clone_id IS NULL) AND ($4::int IS NULL OR g.clone_id = $4) "
             "AND (NOT $5::bool OR g.left_at IS NULL)")
    pool = await _pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT g.guild_id, g.clone_id, g.guild_name, g.member_count, g.owner_id, g.joined_at, g.left_at, "
            "c.bot_username FROM discord_guilds g LEFT JOIN discord_cloned_bots c ON c.clone_id = g.clone_id "
            f"{where} ORDER BY g.member_count DESC NULLS LAST, g.joined_at DESC LIMIT $6 OFFSET $7",
            *args, per_page, offset)
        total = await conn.fetchval(f"SELECT COUNT(*) FROM discord_guilds g {where}", *args)
    return {"rows": [dict(r) for r in rows], "total": int(total or 0)}


async def guild_counts() -> dict:
    """Active servers for the main bot vs clones, straight from the database (no live bot needed)."""
    pool = await _pool()
    async with pool.acquire() as conn:
        r = await conn.fetchrow(
            "SELECT COUNT(*) FILTER (WHERE clone_id IS NULL AND left_at IS NULL) AS main, "
            "COUNT(*) FILTER (WHERE clone_id IS NOT NULL AND left_at IS NULL) AS clones FROM discord_guilds")
    return {"main": int(r["main"] or 0), "clones": int(r["clones"] or 0)}
