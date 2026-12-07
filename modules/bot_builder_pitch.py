# path: modules/bot_builder_pitch.py

"""
Words and rules for every Build Bot button, card and reminder (one place, so the pitch never drifts between the join DM, the
quick start, the server panel, the leaderboard and the website). Pure text plus the one-reminder-per-server claim.
The numbers come from modules/bot_builder.py.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Set

from modules import bot_builder as bb

logger = logging.getLogger(__name__)

SITE_PATH = "/build-your-own-bot/"
FAQ_PATH = "/build-your-own-bot/#faq"
MIN_SERVER_AGE = timedelta(days=3)
MAX_PER_PASS = 5
PASS_HOURS = 12

HEADING = "Tired of paying others instead of getting paid?"


def pitch_text() -> str:
    return "\n".join([
        f"## 💸 {HEADING}",
        "Every month you hand money to someone else for a bot that was never yours, then wait on them, chase them and hope they "
        "don't disappear. That stress never ends.",
        f"**Build Bot** flips it: pay **${bb.PRICE_USD} once** and own a Discord bot of your own, with your name and your "
        "avatar. What you do with it, for your community, your brand or your clients, is up to you.",
        "",
        bb.terms_text(),
    ])


def reminder_text() -> str:
    return "\n".join([
        f"## 😮\u200d💨 {HEADING}",
        f"Stop renting someone else's bot. Pick up to {bb.MAX_FUNCTIONS} functions, pay ${bb.PRICE_USD} once and the bot is yours, "
        "built from PRIME BOT's own modules.",
        "Tap **Build Bot** to start. You sign in with Discord on the web page, so nothing secret goes through this chat.",
        "-# Sent once to this server. Anyone can tap the button.",
    ])


def site_url() -> str:
    import config
    return f"{config.WEBSITE_URL.rstrip('/')}{SITE_PATH}"


def faq_url() -> str:
    import config
    return f"{config.WEBSITE_URL.rstrip('/')}{FAQ_PATH}"


def old_enough(joined_at: Optional[datetime], now: Optional[datetime] = None) -> bool:
    if joined_at is None:
        return True
    now = now or datetime.now(timezone.utc)
    if joined_at.tzinfo is None:
        joined_at = joined_at.replace(tzinfo=timezone.utc)
    return now - joined_at >= MIN_SERVER_AGE


def _key(clone_id) -> int:
    return -1 if clone_id is None else int(clone_id)


async def _pool():
    from database import get_pool
    return await get_pool()


async def nudged_guild_ids(clone_id=None) -> Set[int]:
    try:
        pool = await _pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT guild_id FROM build_bot_nudge WHERE clone_key = $1", _key(clone_id))
        return {int(r["guild_id"]) for r in rows}
    except Exception:
        logger.exception("[build-bot-nudge] couldn't read who was already reminded")
        return set()


async def claim(guild_id: int, clone_id=None) -> bool:
    """True for exactly one caller per server, ever: the row is the claim."""
    pool = await _pool()
    async with pool.acquire() as conn:
        got = await conn.fetchval(
            "INSERT INTO build_bot_nudge (guild_id, clone_key) VALUES ($1, $2) ON CONFLICT DO NOTHING RETURNING 1",
            int(guild_id), _key(clone_id))
    return bool(got)


async def release(guild_id: int, clone_id=None) -> None:
    try:
        pool = await _pool()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM build_bot_nudge WHERE guild_id = $1 AND clone_key = $2", int(guild_id), _key(clone_id))
    except Exception:
        logger.exception("[build-bot-nudge] couldn't give the claim back for guild %s", guild_id)
