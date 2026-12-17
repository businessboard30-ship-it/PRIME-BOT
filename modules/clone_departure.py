# path: modules/clone_departure.py
"""
Clone takeover: the only code that makes an old clone leave a server. It runs inside each CLONE's own process (never the main bot).

A clone leaves a server only when ALL of these hold at the moment it acts (re-checked every time, nothing is remembered from earlier):
  * this process is an ordinary clone (not the main bot) and it is the source of a recorded takeover for that server;
  * that takeover was verified (clone_takeover_servers.verified) and has not already departed;
  * the dashboard still has replacement mode on for the same proposed clone and operations are not paused;
  * the replacement clone is online, installed in that server and its database is reachable;
  * the transfer is 100% complete: status is completed, planned equals moved, and skipped/failed are both zero.
No per-server departure approval is needed. Any failed, partial, skipped or unverified transfer leaves the old bot in that server.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional, Tuple

from modules import clone_server_takeover as sv
from modules import clone_takeover as tk
from modules import clone_transfer as ct
from modules import main_bot_guard as mb

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60


def fully_transferred(row: dict) -> bool:
    """Only a complete, verified transfer qualifies; 98% is not enough."""
    if not row.get("verified") or row.get("status") != "completed":
        return False
    planned = int(row.get("planned") or 0)
    moved = int(row.get("moved") or 0)
    return planned == moved and int(row.get("skipped") or 0) == 0 and int(row.get("failed") or 0) == 0


def decide(row: dict, my_clone_id, *, replacement_state: str, installed: bool, db_ok: bool,
           approvals: Dict[str, dict], selected: Optional[int], paused: bool) -> Tuple[bool, str]:
    """Pure. (leave now?, reason when not)."""
    if mb.is_main(my_clone_id):
        return False, mb.MAIN_MSG
    if row.get("from_clone") != my_clone_id:
        return False, "Not this clone's takeover."
    if row.get("departed_at"):
        return False, "Already departed."
    if not fully_transferred(row):
        return False, "Transfer is not 100% complete and verified; the old bot must stay."
    if row.get("to_clone") != selected:
        return False, "The proposed replacement changed."
    if not installed:
        return False, "Replacement is not installed in this server."
    if not db_ok:
        return False, "Database is not reachable."
    gate = sv.departure_gate(verification={"verified": bool(row.get("verified"))}, replacement_state=replacement_state,
                             approvals=approvals, selected=selected, paused=paused, old=my_clone_id,
                             auto=True)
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
            "SELECT * FROM clone_takeover_servers WHERE from_clone = $1 AND to_clone = $2 AND status = 'completed' AND verified "
            "AND COALESCE(planned, 0) = COALESCE(moved, 0) AND COALESCE(skipped, 0) = 0 AND COALESCE(failed, 0) = 0 "
            "AND departed_at IS NULL",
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
    """Legacy compatibility stub: never leave a server without a fully verified migration."""
    return 0

async def _loop(bot) -> None:
    await bot.wait_until_ready()
    while True:
        try:
            await run_once(bot)
        except Exception:
            logger.exception("[clone-departure] pass failed")
        await asyncio.sleep(INTERVAL_SECONDS)


def install(bot) -> None:
    """Clones only. A clone leaves a server automatically after a 100% verified transfer."""
    if mb.is_main(getattr(bot, "clone_id", None)) or getattr(bot, "_clone_departure_installed", False):
        return
    bot._clone_departure_installed = True
    bot._clone_departure_task = asyncio.create_task(_loop(bot))
