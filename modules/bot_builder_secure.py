# path: modules/bot_builder_secure.py

"""
The secure step of "Build your own bot": the buyer opens a signed link, types their bot token on a web page, and we check it with
Discord, keep ONLY the application id and bot name, and discard the token. The token is never stored, never logged, never put in an
order, a repo or a Discord message (it goes into the owner's own host as DISCORD_TOKEN).
"""

from __future__ import annotations

import logging
import re
from typing import Dict, Optional, Tuple

from database import get_pool
from modules import bot_builder as bb
from modules import bot_builder_store as store

logger = logging.getLogger(__name__)

DB_MODES = ("managed", "own")
MAX_ATTEMPTS = 10                          # token checks per order, so the page cannot be used to test stolen tokens
DISCORD_ME_URL = "https://discord.com/api/v10/users/@me"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{20,40}\.[A-Za-z0-9_\-]{5,10}\.[A-Za-z0-9_\-]{25,60}$")
_GITHUB_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")


def looks_like_token(token: str) -> bool:
    return bool(token) and len(token) <= 120 and bool(_TOKEN_RE.match(token.strip()))


def clean_github(name: str) -> Optional[str]:
    name = (name or "").strip().lstrip("@")
    return name if _GITHUB_RE.match(name) and "--" not in name else None


def clean_db_mode(mode: str) -> Optional[str]:
    mode = (mode or "").strip().lower()
    return mode if mode in DB_MODES else None


async def check_token(token: str) -> Tuple[Optional[Dict], Optional[str]]:
    """Asks Discord who this token belongs to. Returns ({'application_id', 'bot_name'}, None) or (None, error).
    The token lives only in this function's arguments and is never logged or returned."""
    if not looks_like_token(token):
        return None, "That doesn't look like a bot token. Copy it again from the Bot page of your application."
    import aiohttp
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(DISCORD_ME_URL, headers={"Authorization": f"Bot {token.strip()}"}) as resp:
                if resp.status in (401, 403):
                    return None, "Discord says this token isn't valid. Reset it on the Bot page and paste the new one."
                if resp.status != 200:
                    return None, "Discord couldn't check the token right now. Please try again in a moment."
                data = await resp.json()
    except Exception:
        logger.warning("[bot-builder] token check failed to reach Discord")      # no exc_info: keep every trace of the request out of logs
        return None, "Discord couldn't check the token right now. Please try again in a moment."
    if not data.get("bot") or not data.get("id"):
        return None, "That token belongs to a normal account, not a bot. Use the token from the Bot page of your application."
    # For a bot account the user id is the application id.
    return {"application_id": int(data["id"]), "bot_name": str(data.get("username") or "")[:80]}, None


async def count_attempt(build_id: int, owner_user_id: int) -> Optional[Dict]:
    """Counts one token check on an open order and returns the order, or None if there is no such open order or the cap is reached."""
    await store.ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "UPDATE bot_builds SET secure_attempts = secure_attempts + 1, updated_at = NOW() "
            "WHERE id = $1 AND owner_user_id = $2 AND status = ANY($3::text[]) AND secure_attempts < $4 RETURNING *",
            build_id, owner_user_id, list(bb.OPEN_STATUSES), MAX_ATTEMPTS)
    return dict(row) if row else None


async def save_details(build_id: int, owner_user_id: int, application_id: int, bot_name: str, github_username: str, db_mode: str) -> bool:
    await store.ensure_tables()
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "UPDATE bot_builds SET application_id = $3, bot_name = $4, github_username = $5, db_mode = $6, updated_at = NOW() "
            "WHERE id = $1 AND owner_user_id = $2 AND status = ANY($7::text[]) RETURNING id",
            build_id, owner_user_id, application_id, bot_name, github_username, db_mode, list(bb.OPEN_STATUSES))
    return bool(row)
