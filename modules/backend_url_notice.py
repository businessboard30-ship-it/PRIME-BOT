"""DM the owner the API service's current public URL, once per change (so a redeploy on the same URL stays quiet).
The cron worker's BACKEND_URL must match it, so a changed URL is the usual reason cron jobs silently stop."""
import logging
import os

import aiohttp

logger = logging.getLogger(__name__)
_DDL = "CREATE TABLE IF NOT EXISTS backend_url_seen (id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1), url TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
_DDL2 = "ALTER TABLE backend_url_seen ADD COLUMN IF NOT EXISTS resend_token TEXT"


def current_url() -> str:
    domain = (os.getenv("RAILWAY_PUBLIC_DOMAIN") or "").strip()
    if domain:
        return "https://" + domain.rstrip("/")
    return (os.getenv("RAILWAY_STATIC_URL") or "").strip().rstrip("/")


async def notify_if_changed() -> str:
    """Returns what happened (for logs). Never raises."""
    try:
        from config import DISCORD_BOT_TOKEN, DISCORD_OWNER_BROADCAST_IDS, BACKEND_URL_RESEND_TOKEN
        from database import get_pool
        from api.cron_discord_owner_broadcast import _dm_user
        url = current_url()
        if not url:
            return "no RAILWAY_PUBLIC_DOMAIN on this service"
        if not DISCORD_BOT_TOKEN or not DISCORD_OWNER_BROADCAST_IDS:
            return "no bot token or owner id configured"
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_DDL)
            await conn.execute(_DDL2)
            row = await conn.fetchrow("SELECT url, resend_token FROM backend_url_seen WHERE id = 1")
        force = bool(row) and row["resend_token"] != BACKEND_URL_RESEND_TOKEN     # config.BACKEND_URL_RESEND_TOKEN changed
        if row and row["url"] == url and not force:
            return "url unchanged"
        text = (f"🔗 **PRIME-BOT backend URL**\n{url}\n\n"
                "The Cloudflare cron worker's `BACKEND_URL` (cron-worker/wrangler.toml) must be exactly this, "
                f"or broadcasts and cron jobs will not run:\n`BACKEND_URL = \"{url}\"`")
        sent = False
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            for owner_id in DISCORD_OWNER_BROADCAST_IDS:
                err = await _dm_user(session, DISCORD_BOT_TOKEN, int(owner_id), text)
                sent = sent or err is None
                if err:
                    logger.warning("backend url DM failed: %s", err)
        if sent:                                    # remember only after a real delivery, so a failed DM retries next start
            async with pool.acquire() as conn:
                await conn.execute("INSERT INTO backend_url_seen (id, url, resend_token) VALUES (1, $1, $2) ON CONFLICT (id) DO UPDATE SET url = EXCLUDED.url, resend_token = EXCLUDED.resend_token, updated_at = NOW()", url, BACKEND_URL_RESEND_TOKEN)
        return "dm sent" if sent else "dm failed"
    except Exception:
        logger.exception("backend url notice failed")
        return "crashed"
