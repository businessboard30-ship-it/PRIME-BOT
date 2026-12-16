# path: modules/clone_progress.py
"""Live per-table progress of a running takeover transfer. Written on its own connection so it is visible while the
transfer's transaction is still open. Purely informational: a failure here never affects the transfer."""
from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)
STALE_SECONDS = 600


async def _ensure(conn) -> None:
    await conn.execute("CREATE TABLE IF NOT EXISTS clone_transfer_progress (guild_id BIGINT NOT NULL, from_clone INTEGER NOT NULL, "
                       "done INTEGER NOT NULL, total INTEGER NOT NULL, table_name TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), "
                       "PRIMARY KEY (guild_id, from_clone))")


async def report(guild_id: int, old: int, done: int, total: int, table: str = "") -> None:
    try:
        from database import get_pool
        async with (await get_pool()).acquire() as conn:
            await _ensure(conn)
            await conn.execute("INSERT INTO clone_transfer_progress (guild_id, from_clone, done, total, table_name) VALUES ($1,$2,$3,$4,$5) "
                               "ON CONFLICT (guild_id, from_clone) DO UPDATE SET done = EXCLUDED.done, total = EXCLUDED.total, "
                               "table_name = EXCLUDED.table_name, updated_at = NOW()", guild_id, old, done, total, table)
    except Exception:
        logger.warning("[takeover] could not record progress for guild %s", guild_id, exc_info=True)


async def read(guild_id: int, old: int) -> Dict[str, Any]:
    from database import get_pool
    async with (await get_pool()).acquire() as conn:
        await _ensure(conn)
        r = await conn.fetchrow("SELECT done, total, table_name, updated_at > NOW() - make_interval(secs => $3) AS fresh "
                                "FROM clone_transfer_progress WHERE guild_id = $1 AND from_clone = $2", guild_id, old, STALE_SECONDS)
    if not r or not r["fresh"]:
        return {"known": False}
    return {"known": True, "done": r["done"], "total": r["total"], "table": r["table_name"],
            "percent": round(100 * r["done"] / r["total"]) if r["total"] else 100}
