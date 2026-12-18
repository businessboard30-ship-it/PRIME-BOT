# path: modules/clone_departure.py
"""
Clone takeover: the only code that makes an old clone leave a server. It runs inside each CLONE's own process (never the main bot).

A clone leaves a server only when ALL of these hold at the moment it acts (re-checked every time, nothing is remembered from earlier):
  * this process is an ordinary clone (not the main bot) and it is the source of a recorded takeover for that server;
  * that takeover was verified (clone_takeover_servers.verified) and has not already departed;
  * the dashboard still has replacement mode on for the same proposed clone and operations are not paused;
  * the replacement clone is online, installed in that server and its database is reachable;
  * the owner either marked the server ready for departure (an explicit dashboard action), or the SEPARATE auto-departure approval is on.
Any failed check leaves the bot where it is. A failed or partial transfer is never verified, so it can never reach this point.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, Optional, Tuple

from modules import clone_server_takeover as sv
from modules import clone_takeover as tk
from modules import clone_transfer as ct
from modules import main_bot_guard as mb

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60

# The 48-hour "leave servers that never added the new bot" rule is paused. Set CLONE_OVERDUE_LEAVE=1 to turn it back on.
# Leaving after a fully verified transfer is a separate path (run_once) and is not affected.
OVERDUE_LEAVE_ENABLED = os.environ.get("CLONE_OVERDUE_LEAVE", "").strip() == "1"


def is_support_server(guild_id) -> bool:
    """The support server is never left by any clone, whatever the takeover state says."""
    try:
        from config import DISCORD_SUPPORT_SERVER_ID
        return bool(DISCORD_SUPPORT_SERVER_ID) and int(guild_id) == int(DISCORD_SUPPORT_SERVER_ID)
    except Exception:
        return False


def decide(row: dict, my_clone_id, *, replacement_state: str, installed: bool, db_ok: bool,
           approvals: Dict[str, dict], selected: Optional[int], paused: bool) -> Tuple[bool, str]:
    """Pure. (leave now?, reason when not)."""
    if mb.is_main(my_clone_id):
        return False, mb.MAIN_MSG
    if row.get("from_clone") != my_clone_id:
        return False, "Not this clone's takeover."
    if is_support_server(row.get("guild_id")):
        return False, "The support server is never left."
    if row.get("departed_at"):
        return False, "Already departed."
    # Never trust the boolean alone: require the persisted completed totals to prove
    # that every planned row moved, with no skips or failures.
    try:
        fully_verified = (
            bool(row.get("verified"))
            and row.get("status") == "completed"
            and int(row.get("planned")) == int(row.get("moved"))
            and int(row.get("skipped") or 0) == 0
            and int(row.get("failed") or 0) == 0
        )
    except (TypeError, ValueError):
        fully_verified = False
    if not fully_verified:
        return False, "Transfer is not 100% verified."
    if row.get("to_clone") != selected:
        return False, "The proposed replacement changed."
    if not installed:
        return False, "Replacement is not installed in this server."
    if not db_ok:
        return False, "Database is not reachable."
    gate = sv.departure_gate(verification={"verified": bool(row.get("verified"))}, replacement_state=replacement_state,
                             approvals=approvals, selected=selected, paused=paused, old=my_clone_id,
                             auto=not row.get("departure_ready"))
    return gate["allowed"], gate["why"]


async def _record(kind: str, guild_id: int, row: dict, detail: Optional[dict] = None, departed: bool = False) -> None:
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await tk._ensure_approvals(conn)
        await tk._log(conn, kind, None, {"guild_id": guild_id, "from": row["from_clone"], "to": row["to_clone"], **(detail or {})})
        if departed:
            await conn.execute("UPDATE clone_takeover_servers SET departed_at = NOW(), departure_ready = FALSE, updated_at = NOW() "
                               "WHERE guild_id = $1 AND from_clone = $2 AND to_clone = $3", guild_id, row["from_clone"], row["to_clone"])


async def act(bot, row: dict, ctx: Dict[str, Any]) -> str:
    """Decide and, only if allowed, leave. Returns 'left', 'skipped' or 'error'."""
    ok, why = decide(row, getattr(bot, "clone_id", None), **ctx)
    if not ok:
        return "skipped"
    guild = bot.get_guild(int(row["guild_id"]))
    if guild is None:
        return "skipped"
    try:
        await guild.leave()
    except Exception as e:
        logger.exception("[clone-departure] leaving guild %s failed", row["guild_id"])
        await _record("departure_error", int(row["guild_id"]), row, {"why": e.__class__.__name__})
        return "error"
    await _record("left_server", int(row["guild_id"]), row, departed=True)
    from modules import clone_quiet as cq
    try:
        async with (await sv._pool()).acquire() as conn:
            await cq.unquiet(conn, int(row["guild_id"]), row["from_clone"])
    except Exception:
        logger.exception("[clone-departure] could not clear quiet state for guild %s", row["guild_id"])
    return "left"


async def run_once(bot) -> Dict[str, int]:
    out = {"left": 0, "skipped": 0, "error": 0}
    my = getattr(bot, "clone_id", None)
    if mb.is_main(my):
        return out
    st = await tk.get_approval_state()
    if st["selected"] is None or st["paused"]:
        return out
    if not tk.in_scope(my, st.get("source")):
        return out
    pool = await sv._pool()
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        rows = [dict(r) for r in await conn.fetch(
            "SELECT * FROM clone_takeover_servers WHERE from_clone = $1 AND to_clone = $2 AND verified AND departed_at IS NULL",
            my, st["selected"])]
        ctxs = []
        for r in rows:
            c = await sv._replacement_context(conn, int(r["guild_id"]), st["selected"])
            ctxs.append({"replacement_state": c["state"], "installed": c["installed"], "db_ok": c["db_ok"],
                         "approvals": st["approvals"], "selected": st["selected"], "paused": st["paused"]})
    # A server that paid to keep this clone is never left.
    from modules import clone_redirect
    async with pool.acquire() as conn:
        await clone_redirect._table(conn)
        kept = {r["guild_id"] for r in await conn.fetch("SELECT guild_id FROM clone_moved_guilds WHERE clone_id = $1 AND paid", my)}
    for r, ctx in zip(rows, ctxs):
        if r["guild_id"] in kept:
            continue
        out[await act(bot, r, ctx)] += 1
    return out


async def leave_overdue(bot) -> int:
    """Leave servers told 48+ hours ago that still have not added the new bot. Paid and held servers stay."""
    if not OVERDUE_LEAVE_ENABLED:
        return 0
    from modules import clone_redirect as cr
    my = getattr(bot, "clone_id", None)
    if mb.is_main(my):
        return 0
    st = await tk.get_approval_state()
    sel = st["selected"]
    if sel is None or my == sel or not tk.in_scope(my, st.get("source")):
        return 0
    if not all(tk.usable(k, st["approvals"], sel, st["paused"]) for k in ("replacement_mode", "auto_departure")):
        return 0
    async with (await sv._pool()).acquire() as conn:
        await sv._ensure(conn)
        await cr._table(conn)
        await cr._notice_table(conn)
        due = await conn.fetch(
            "SELECT guild_id FROM clone_leave_notices n WHERE clone_id = $1 AND timed AND sent_at < NOW() - make_interval(hours => $2) "
            "AND NOT EXISTS (SELECT 1 FROM clone_moved_guilds m WHERE m.clone_id = $1 AND m.guild_id = n.guild_id AND m.paid) "
            "AND NOT EXISTS (SELECT 1 FROM clone_takeover_holds h WHERE h.from_clone = $1 AND h.guild_id = n.guild_id)",
            my, cr.LEAVE_AFTER_HOURS)
        gone = []
        for r in due:
            ctx = await sv._replacement_context(conn, r["guild_id"], sel)
            if ctx["state"] == ct.LIVE and ctx["db_ok"] and not ctx["installed"]:
                gone.append(r["guild_id"])
    left = 0
    for guild_id in gone:
        if is_support_server(guild_id):
            continue
        guild = bot.get_guild(guild_id)
        if guild is None:
            continue
        try:
            await guild.leave()
            left += 1
            await _record("left_after_48h", guild_id, {"from_clone": my, "to_clone": sel})
        except Exception:
            logger.exception("[clone-departure] leaving guild %s failed", guild_id)
    return left


async def _loop(bot) -> None:
    await bot.wait_until_ready()
    while True:
        try:
            await run_once(bot)
            await leave_overdue(bot)
        except Exception:
            logger.exception("[clone-departure] pass failed")
        await asyncio.sleep(INTERVAL_SECONDS)


def install(bot) -> None:
    """Clones only. Idle unless a verified takeover exists AND the dashboard approvals allow leaving."""
    if mb.is_main(getattr(bot, "clone_id", None)) or getattr(bot, "_clone_departure_installed", False):
        return
    bot._clone_departure_installed = True
    bot._clone_departure_task = asyncio.create_task(_loop(bot))
