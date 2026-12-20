"""Owner dashboard -> clone bot jobs. The web process never holds a clone's token, so to make a clone leave a server
or report its permissions there, the web side writes a row to owner_clone_jobs and the clone's own process
(discord_bot/cogs/owner_clone_jobs.py) does it with its own token and writes the result back."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)

KINDS = ("leave", "permissions")
WAIT_SECONDS = 12.0          # how long the web request waits for the clone to answer
FRESH_SECONDS = 120          # a job older than this is never picked up (the request has long given up)


async def _pool():
    from database import get_pool
    return await get_pool()


async def enqueue(clone_id: int, kind: str, guild_id: int) -> int:
    if kind not in KINDS:
        raise ValueError("unknown job kind")
    pool = await _pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM owner_clone_jobs WHERE created_at < NOW() - INTERVAL '1 day'")
        return int(await conn.fetchval(
            "INSERT INTO owner_clone_jobs (clone_id, kind, guild_id) VALUES ($1, $2, $3) RETURNING id",
            int(clone_id), kind, int(guild_id)))


async def claim(clone_id: int) -> Optional[dict]:
    """The clone's side: take its oldest fresh pending job, or None."""
    pool = await _pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """UPDATE owner_clone_jobs SET status = 'running', started_at = NOW()
               WHERE id = (SELECT id FROM owner_clone_jobs
                           WHERE clone_id = $1 AND status = 'pending'
                             AND created_at > NOW() - make_interval(secs => $2)
                           ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
               RETURNING id, kind, guild_id""", int(clone_id), float(FRESH_SECONDS))
    return dict(row) if row else None


async def finish(job_id: int, ok: bool, result: dict) -> None:
    pool = await _pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE owner_clone_jobs SET status = $2, result = $3, done_at = NOW() WHERE id = $1",
                           int(job_id), "done" if ok else "failed", json.dumps(result))


async def wait_for(job_id: int, timeout: float = WAIT_SECONDS) -> Optional[dict]:
    """The web side: poll until the clone has answered. None = no answer in time (clone stopped or busy)."""
    deadline = time.monotonic() + timeout
    pool = await _pool()
    while True:
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT status, result FROM owner_clone_jobs WHERE id = $1", int(job_id))
        if row and row["status"] in ("done", "failed"):
            try:
                return json.loads(row["result"] or "{}")
            except ValueError:
                return {"ok": False, "message": "The clone sent an unreadable answer."}
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(0.5)


async def ask(clone_id: int, kind: str, guild_id: int) -> Optional[dict]:
    """Enqueue and wait. Never raises: a database problem reads as no answer."""
    try:
        return await wait_for(await enqueue(clone_id, kind, guild_id))
    except Exception:
        logger.exception("owner clone job failed")
        return None
