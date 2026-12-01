"""Where cron/broadcast alerts go: their own private #cron-logs channel (channel id + webhook), stored in the database like
modules/log_feed_store.py so the API service, the cron worker and the main bot all use the same place. Created by the main bot.
The webhook URL is a secret: never log or show it."""
import time
from typing import Optional, Tuple

from modules.log_feed_store import valid_webhook_url

AUTO_NAME = "cron-logs"
AUTO_TOPIC = "Private feed for cron job errors and stuck broadcasts (auto-created)."
_DDL = ("CREATE TABLE IF NOT EXISTS bot_cron_feed (id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1), channel_id BIGINT, "
        "webhook_url TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())")
_cache: Tuple[float, Optional[int], Optional[str]] = (0.0, None, None)


async def _pool():
    from database import get_pool
    return await get_pool()


async def get_strict() -> Tuple[Optional[int], Optional[str]]:
    """(channel_id, webhook_url); raises real database errors."""
    global _cache
    pool = await _pool()
    async with pool.acquire() as conn:
        await conn.execute(_DDL)
        row = await conn.fetchrow("SELECT channel_id, webhook_url FROM bot_cron_feed WHERE id = 1")
    cid = int(row["channel_id"]) if row and row["channel_id"] else None
    url = row["webhook_url"] if row and valid_webhook_url(row["webhook_url"]) else None
    _cache = (time.time(), cid, url)
    return cid, url


async def get() -> Tuple[Optional[int], Optional[str]]:
    try:
        return await get_strict()
    except Exception:
        return _cache[1], _cache[2]


async def save(channel_id: Optional[int], webhook_url: Optional[str]) -> None:
    global _cache
    url = webhook_url if valid_webhook_url(webhook_url) else None
    pool = await _pool()
    async with pool.acquire() as conn:
        await conn.execute(_DDL)
        await conn.execute(
            "INSERT INTO bot_cron_feed (id, channel_id, webhook_url) VALUES (1, $1, $2) "
            "ON CONFLICT (id) DO UPDATE SET channel_id = EXCLUDED.channel_id, webhook_url = EXCLUDED.webhook_url, updated_at = NOW()",
            channel_id, url)
    _cache = (time.time(), channel_id, url)
