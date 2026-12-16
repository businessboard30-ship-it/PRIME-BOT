# path: modules/clone_takeover.py
"""
Clone Management (takeover plan, phases 1 and 2): a read-only overview of every clone, plus the owner's
*proposed* replacement.

Selecting a replacement is preparation only. Nothing in this module moves data, redirects commands, stops a
bot or approves a transfer, and no other code reads the selection to do so. Later phases add their own
explicit approvals. Metrics we do not collect are returned as None and shown as "unavailable".
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from modules import clone_transfer as ct

logger = logging.getLogger(__name__)


async def _pool():
    from database import get_pool
    return await get_pool()


async def _ensure(conn) -> None:
    # one row at most: the current proposal
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS clone_replacement_selection (id SMALLINT PRIMARY KEY CHECK (id = 1), "
        "clone_id INTEGER NOT NULL, selected_by BIGINT NOT NULL, selected_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")


async def get_selection() -> Optional[Dict[str, Any]]:
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        row = await conn.fetchrow("SELECT clone_id, selected_by, selected_at FROM clone_replacement_selection WHERE id = 1")
    return dict(row) if row else None


async def set_selection(clone_id: Optional[int], by_user: int) -> None:
    """Store (or with None, clear) the proposal. Writes this one table and nothing else."""
    pool = await _pool()
    async with pool.acquire() as conn:
        await _ensure(conn)
        if clone_id is None:
            await conn.execute("DELETE FROM clone_replacement_selection WHERE id = 1")
        else:
            await conn.execute(
                "INSERT INTO clone_replacement_selection (id, clone_id, selected_by) VALUES (1, $1, $2) "
                "ON CONFLICT (id) DO UPDATE SET clone_id = EXCLUDED.clone_id, selected_by = EXCLUDED.selected_by, "
                "selected_at = NOW()", clone_id, by_user)


def build_cards(rows: List[dict], health: Optional[List[dict]], selected: Optional[int],
                now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Pure: merge clone rows with server/member counts. health=None means the counts could not be read."""
    now = now or datetime.now(timezone.utc)
    by_id = {h["clone_id"]: h for h in (health or [])}
    out = []
    for r in rows:
        cid = r["clone_id"]
        h = by_id.get(cid)
        state = ct.classify_source(r, r.get("last_heartbeat"), now)
        is_selected = cid == selected
        warnings = []
        if state == ct.DOWN:
            warnings.append("No heartbeat in the last 20 minutes." if r.get("last_heartbeat") else "Has never sent a heartbeat.")
        if is_selected and state != ct.LIVE:
            warnings.append("Proposed replacement is not online.")
        out.append({
            "clone_id": cid,
            "bot_username": r.get("bot_username"),
            "bot_user_id": None if r.get("bot_user_id") is None else str(r["bot_user_id"]),
            "application_id": None if r.get("application_id") is None else str(r["application_id"]),
            "status": r.get("status"),
            "state": "online" if state == ct.LIVE else "offline" if state == ct.DOWN else "stopped",
            "last_heartbeat": r.get("last_heartbeat"),
            "servers": None if h is None else int(h.get("servers") or 0),
            "members": None if h is None else int(h.get("members") or 0),
            "role": "Proposed Replacement" if is_selected else "Active Clone" if r.get("status") == "active" else "Stopped",
            "eligible": r.get("status") == "active",
            "warnings": warnings,
        })
    return out


async def overview(limit: int = 100) -> Dict[str, Any]:
    from database import db
    from modules import admin_clones as acl
    rows = await acl.list_clones(limit)
    try:
        health = await db.get_clone_health_rows()
    except Exception:
        logger.exception("[clone-takeover] server counts unavailable")
        health = None
    selection = await get_selection()
    try:
        approved = await ct.list_authorizations()
    except Exception:
        logger.exception("[clone-takeover] transfer approvals unavailable")
        approved = None
    return {
        "cards": build_cards(rows, health, selection["clone_id"] if selection else None),
        "selection": selection,
        "approved_transfers": approved,
    }
