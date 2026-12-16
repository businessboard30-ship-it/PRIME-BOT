# path: modules/clone_retirement.py
"""
Clone takeover: final retirement of ONE old clone, only from the owner dashboard. Reuses admin_clones.stop() (marks the clone inactive; the
supervisor then shuts the process down). It never deletes data, tokens or the clone's record.

Refused unless ALL hold (pure retirement_refusal(), unit tested):
  * the clone is an ordinary clone, not the main bot and not the proposed replacement;
  * "final_retirement" is switched on for the current proposed replacement, and operations are not paused;
  * the replacement is online;
  * the old clone is in no server any more (every server handled: departed or already gone);
  * none of its takeover transfers is unverified (a failed or partial transfer blocks retirement).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Set

from modules import clone_takeover as tk
from modules import clone_transfer as ct
from modules import main_bot_guard as mb

logger = logging.getLogger(__name__)


def retirement_refusal(clone_id, selected: Optional[int], approvals: Dict[str, dict], paused: bool, remaining_servers: int,
                       unverified: int, replacement_state: str) -> str:
    """Pure. '' when allowed, otherwise why not."""
    if mb.is_main(clone_id):
        return mb.MAIN_MSG
    if selected is None:
        return "Propose a replacement clone first."
    if clone_id == selected:
        return "The proposed replacement cannot be retired."
    if not tk.usable("final_retirement", approvals, selected, paused):
        return "Final retirement is not approved (or operations are paused)."
    if replacement_state != ct.LIVE:
        return "The replacement is not online."
    if remaining_servers > 0:
        return f"This clone is still in {remaining_servers} server(s). Every server must be handled first."
    if unverified > 0:
        return f"{unverified} takeover transfer(s) for this clone are not verified."
    return ""


async def _pool():
    from database import get_pool
    return await get_pool()


async def _ensure(conn) -> None:
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_retired (clone_id INTEGER PRIMARY KEY, retired_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), "
                       "retired_by BIGINT, replacement_clone_id INTEGER)")


async def retired_ids() -> Set[int]:
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        return {r["clone_id"] for r in await conn.fetch("SELECT clone_id FROM clone_retired")}


async def check(clone_id: int) -> Dict[str, Any]:
    """Read-only: the facts and the verdict for the confirmation screen."""
    from database import db
    from modules import clone_server_takeover as sv
    st = await tk.get_approval_state()
    pool = await _pool()
    async with pool.acquire() as conn:
        await sv._ensure(conn)
        remaining = int(await conn.fetchval("SELECT COUNT(*) FROM discord_guilds WHERE clone_id = $1 AND left_at IS NULL", clone_id) or 0)
        unverified = int(await conn.fetchval("SELECT COUNT(*) FROM clone_takeover_servers WHERE from_clone = $1 AND NOT verified", clone_id) or 0)
    sel = st["selected"]
    rrow = await db.get_discord_clone(sel) if sel is not None else None
    rstate = ct.classify_source(rrow, await db.get_discord_clone_heartbeat(sel)) if rrow else ct.REMOVED
    why = retirement_refusal(clone_id, sel, st["approvals"], st["paused"], remaining, unverified, rstate)
    return {"clone_id": clone_id, "allowed": not why, "why": why, "remaining_servers": remaining, "unverified": unverified}


async def retire(clone_id: int, by_user: int) -> Dict[str, Any]:
    from modules import admin_clones as acl
    c = await check(clone_id)
    pool = await _pool()
    if not c["allowed"]:
        async with pool.acquire() as conn:
            await tk._ensure_approvals(conn)
            await tk._log(conn, "retirement_refused", by_user, {"clone_id": clone_id, "why": c["why"]})
        return {"ok": False, "why": c["why"]}
    problem = await acl.stop(clone_id)
    if problem and "already stopped" not in problem:
        return {"ok": False, "why": problem}
    sel = (await tk.get_approval_state())["selected"]
    async with pool.acquire() as conn:
        await _ensure(conn)
        await conn.execute("INSERT INTO clone_retired (clone_id, retired_by, replacement_clone_id) VALUES ($1, $2, $3) "
                           "ON CONFLICT (clone_id) DO NOTHING", clone_id, by_user, sel)
        await tk._ensure_approvals(conn)
        await tk._log(conn, "clone_retired", by_user, {"clone_id": clone_id, "replacement": sel})
    return {"ok": True, "message": f"Clone #{clone_id} retired. {acl.STOP_NOTE} Its data and record are kept."}
