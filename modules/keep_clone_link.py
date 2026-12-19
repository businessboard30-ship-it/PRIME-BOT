"""Signed web checkout links (Gumroad) for "Keep this bot", usable while the clone process is parked.

The link is served by the API service (api/keep_clone_checkout.py), never by the clone. The signature only proves
the link was issued by this bot for that (server, clone) pair; it grants nothing by itself. A server is unlocked only
by the verified Gumroad ping (gumroad_payments.process_gumroad_ping) -> clone_redirect.mark_paid.

The signing secret is created automatically and stored in the database (bot_global_settings), so the API service and
the clone service share it with no Railway variable. KEEP_CLONE_LINK_SECRET, if set, still wins.
"""
import hashlib
import hmac
import os
import secrets
from typing import Optional

SETTING_KEY = "keep_clone_link_secret"
_cached: Optional[str] = None


async def ensure_secret() -> None:
    """Load (or create once) the shared secret. Safe to call often: it is cached after the first success."""
    global _cached
    if _cached or os.environ.get("KEEP_CLONE_LINK_SECRET"):
        return
    from database import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO bot_global_settings (key, value, updated_at) VALUES ($1, $2, NOW()) ON CONFLICT (key) DO NOTHING",
            SETTING_KEY, secrets.token_hex(32))      # two services racing: the first insert wins, both then read it back
        _cached = await conn.fetchval("SELECT value FROM bot_global_settings WHERE key = $1", SETTING_KEY)


def _secret() -> bytes:
    return (os.environ.get("KEEP_CLONE_LINK_SECRET") or _cached or "").encode()


def sign(guild_id: int, clone_id: int) -> str:
    return hmac.new(_secret(), f"keepclone:{int(guild_id)}:{int(clone_id)}".encode(), hashlib.sha256).hexdigest()[:32]


def verify(guild_id: int, clone_id: int, sig: Optional[str]) -> bool:
    if not _secret() or not sig:
        return False
    try:
        return hmac.compare_digest(sign(guild_id, clone_id), str(sig))
    except Exception:
        return False


def checkout_url(guild_id: int, clone_id: int) -> Optional[str]:
    """None until the secret is loaded: callers then simply omit the button."""
    if not _secret() or not guild_id or not clone_id:
        return None
    import config
    return f"{config.PUBLIC_BASE_URL}/api/keep_clone_checkout?g={int(guild_id)}&c={int(clone_id)}&s={sign(guild_id, clone_id)}"
