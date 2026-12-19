"""Per-clone private support-server channel and webhook for bot-added alerts.

The main bot provisions these channels because clone processes are not members of
the support server. Each clone posts through its own webhook; webhook URLs never
appear in logs or user-facing output.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

from modules.log_feed_store import valid_webhook_url

_DDL = """CREATE TABLE IF NOT EXISTS bot_clone_join_feeds (
    clone_id BIGINT PRIMARY KEY,
    channel_id BIGINT NOT NULL,
    webhook_url TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)"""


async def _pool():
    from database import get_pool
    return await get_pool()


async def get(clone_id: int) -> Tuple[Optional[int], Optional[str]]:
    pool = await _pool()
    async with pool.acquire() as conn:
        await conn.execute(_DDL)
        row = await conn.fetchrow(
            "SELECT channel_id, webhook_url FROM bot_clone_join_feeds WHERE clone_id = $1",
            int(clone_id))
    if not row:
        return None, None
    url = row["webhook_url"] if valid_webhook_url(row["webhook_url"]) else None
    return (int(row["channel_id"]) if row["channel_id"] else None), url


async def save(clone_id: int, channel_id: int, webhook_url: str) -> None:
    if not valid_webhook_url(webhook_url):
        raise ValueError("Invalid Discord webhook URL")
    pool = await _pool()
    async with pool.acquire() as conn:
        await conn.execute(_DDL)
        await conn.execute(
            """INSERT INTO bot_clone_join_feeds (clone_id, channel_id, webhook_url)
               VALUES ($1, $2, $3)
               ON CONFLICT (clone_id) DO UPDATE SET
                 channel_id = EXCLUDED.channel_id,
                 webhook_url = EXCLUDED.webhook_url,
                 updated_at = NOW()""",
            int(clone_id), int(channel_id), webhook_url)
